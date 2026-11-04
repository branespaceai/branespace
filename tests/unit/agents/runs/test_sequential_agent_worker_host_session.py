from __future__ import annotations

import copy
import pickle
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.agent_worker import diagnostics
from branespace.app.runtime.agent_worker.host_protocol import _dispatch_host_operation
from branespace.app.runtime.agent_worker.semantic_protocol import (
    _AgentRunSequentialWorkerOperationRequest,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.activity import (
    _bind_sequential_agent_activity_sink,
)
from branespace.app.services.agents.runs.sequential.execution.host.session import (
    SequentialAgentWorkerHostSessionUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_contracts import (
    SequentialAgentHostCallbacksFreezeProof,
    _create_host_callbacks_freeze_proof,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from tests.unit.agents.runs import _sequential_agent_worker_host_fixtures as fixtures


class SequentialAgentWorkerHostSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.collaborators = fixtures._ConcreteCollaboratorHarness(self)

    def test_skill_catalog_writer_failure_is_logged_before_the_host_is_retired(self):
        host, *_ = self.collaborators.host(memory_mode="disabled")

        def catalog(payload):
            raise TransactionAdmissionBusy("PRIVATE_CATALOG_CANARY")

        host._skill_resources = SimpleNamespace(catalog=catalog)
        request = _AgentRunSequentialWorkerOperationRequest(
            operation="skill_catalog", operation_ordinal=1, payload={}
        )
        with self.assertLogs(diagnostics._LOGGER, level="WARNING") as logs:
            result = _dispatch_host_operation(host, request, run_id=fixtures._RUN_ID)
        self.assertEqual(result.state, "failed")
        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            fixtures._deliver(host, operation="skill_catalog", ordinal=1)
        self.assertEqual(host.state_snapshot().durable_callback_attempt_count, 0)
        message = "\n".join(logs.output)
        self.assertIn("worker_operation=skill_catalog", message)
        self.assertIn("database_errors=storage_admission_busy", message)
        self.assertNotIn("CANARY", message)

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
            "memory_pair",
            "memory_fact_owner",
            "memory_revalidate",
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

    def test_native_tools_share_durable_ordinals_and_preserve_exact_payloads(self) -> None:
        host, predicate, _, model, _ = self.collaborators.host(
            memory_mode="disabled",
            native_roles=(
                SequentialMoveRole.IMAGE_GENERATION,
                SequentialMoveRole.WEB_SEARCH,
            ),
        )
        image = self.collaborators.image
        web = self.collaborators.web
        assert image is not None
        assert web is not None

        host.seal_base_blocks(
            operation_ordinal=1,
            payload=fixtures._seal_payload(("goal",), start=0),
        )
        fixtures._deliver(host, operation="seal_base", ordinal=1)
        model_result = host.invoke_bound_model_inference(
            operation_ordinal=2,
            payload=fixtures._model_payload(("base", 0)),
        )
        self.assertEqual(model_result["output"][0]["text"], "model output 1")
        fixtures._deliver(host, operation="model_inference", ordinal=2)

        image.next_sequence = 2
        image_result = host.generate_bound_image(
            operation_ordinal=3,
            payload={"prompt": "  retain prompt padding  ", "display_name": "generated.png"},
        )
        self.assertEqual(image_result, image.result)
        fixtures._deliver(host, operation="image_generation", ordinal=3)

        web.next_sequence = 3
        web_result = host.search_bound_web(
            operation_ordinal=4,
            payload={"query": "  retain query padding  "},
        )
        self.assertEqual(web_result, web.result)
        fixtures._deliver(host, operation="web_search", ordinal=4)

        self.assertEqual(model.layouts[0].text_inputs, ("goal",))
        self.assertEqual(
            image.calls,
            [{"prompt": "  retain prompt padding  ", "display_name": "generated.png"}],
        )
        self.assertEqual(web.calls, [{"query": "  retain query padding  "}])
        self.assertEqual(
            predicate.frame_checks,
            [
                (SequentialMoveRole.MODEL_INFERENCE, 1),
                (SequentialMoveRole.IMAGE_GENERATION, 2),
                (SequentialMoveRole.WEB_SEARCH, 3),
            ],
        )
        state = host.state_snapshot()
        self.assertEqual(state.semantic_operation_count, 4)
        self.assertEqual(state.durable_callback_attempt_count, 3)
        self.assertEqual(state.delivered_frame_count, 4)

    def test_native_image_metadata_bound_and_execution_profile_compatibility(self) -> None:
        maximum_image_bytes = 8 * 1024 * 1024
        for execution_profile in (
            "agent.run.sequential.conversation_tools_trusted_host.v4",
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
        ):
            with self.subTest(execution_profile=execution_profile):
                host, _, _, _, _ = self.collaborators.host(
                    memory_mode="disabled",
                    native_roles=(SequentialMoveRole.IMAGE_GENERATION,),
                    native_execution_profile=execution_profile,
                )
                image = self.collaborators.image
                assert image is not None
                image.result["artifact"]["size_bytes"] = maximum_image_bytes

                result = host.generate_bound_image(
                    operation_ordinal=1,
                    payload={"prompt": "render one image", "display_name": "generated.png"},
                )

                self.assertEqual(result["artifact"]["size_bytes"], maximum_image_bytes)
                fixtures._deliver(host, operation="image_generation", ordinal=1)

        oversized_host, _, _, _, _ = self.collaborators.host(
            memory_mode="disabled",
            native_roles=(SequentialMoveRole.IMAGE_GENERATION,),
        )
        oversized_image = self.collaborators.image
        assert oversized_image is not None
        oversized_image.result["artifact"]["size_bytes"] = maximum_image_bytes + 1

        oversized = oversized_host.generate_bound_image(
            operation_ordinal=1,
            payload={"prompt": "render one image", "display_name": "generated.png"},
        )

        self.assertEqual(oversized["reason"], "response_invalid")
        fixtures._deliver(oversized_host, operation="image_generation", ordinal=1)

    def test_absent_native_tool_fails_without_allocating_a_durable_ordinal(self) -> None:
        host, predicate, _, _, _ = self.collaborators.host(memory_mode="disabled")

        result = host.generate_bound_image(
            operation_ordinal=1,
            payload={"prompt": "render one image", "display_name": "generated.png"},
        )
        self.assertEqual(result["role"], "image_generation")
        self.assertEqual(result["reason"], "unavailable")
        fixtures._deliver(host, operation="image_generation", ordinal=1)

        state = host.state_snapshot()
        self.assertEqual(state.durable_callback_attempt_count, 0)
        self.assertEqual(predicate.frame_checks, [])
        self.assertTrue(state.poisoned)
        self.assertFalse(state.outcome_unknown)

    def test_native_tool_presence_and_authority_affinity_rejects_substitution(self) -> None:
        for substitution in ("image_missing", "image_lifecycle", "image_role", "image_type"):
            with self.subTest(substitution=substitution), self.assertRaises(TypeError):
                self.collaborators.host(
                    memory_mode="disabled",
                    native_roles=(SequentialMoveRole.IMAGE_GENERATION,),
                    substitution=substitution,
                )

    def test_native_tool_known_failure_and_uncertainty_remain_distinct(self) -> None:
        known_host, known_predicate, _, _, _ = self.collaborators.host(
            memory_mode="disabled",
            native_roles=(SequentialMoveRole.IMAGE_GENERATION,),
        )
        known_image = self.collaborators.image
        assert known_image is not None
        known_image.failure_reason = "provider_failed"

        known = known_host.generate_bound_image(
            operation_ordinal=1,
            payload={"prompt": "render one image", "display_name": "generated.png"},
        )
        self.assertEqual(known["reason"], "provider_failed")
        fixtures._deliver(known_host, operation="image_generation", ordinal=1)
        self.assertEqual(
            known_predicate.frame_checks,
            [(SequentialMoveRole.IMAGE_GENERATION, 1)],
        )
        self.assertFalse(known_host.prior_effect_or_commit_uncertainty_recorded())

        rejected_host, rejected_predicate, _, _, _ = self.collaborators.host(
            memory_mode="disabled",
            native_roles=(SequentialMoveRole.IMAGE_GENERATION,),
        )
        rejected_image = self.collaborators.image
        assert rejected_image is not None
        rejected_image.failure_reason = "request_invalid"

        rejected = rejected_host.generate_bound_image(
            operation_ordinal=1,
            payload={"prompt": "render one image", "display_name": "generated.png"},
        )
        self.assertEqual(rejected["reason"], "unavailable")
        fixtures._deliver(rejected_host, operation="image_generation", ordinal=1)
        self.assertEqual(
            rejected_predicate.frame_checks,
            [(SequentialMoveRole.IMAGE_GENERATION, 1)],
        )
        self.assertFalse(rejected_host.prior_effect_or_commit_uncertainty_recorded())

        uncertain_host, uncertain_predicate, _, _, _ = self.collaborators.host(
            memory_mode="disabled",
            native_roles=(SequentialMoveRole.WEB_SEARCH,),
        )
        uncertain_web = self.collaborators.web
        assert uncertain_web is not None
        uncertain_web.failure_reason = "outcome_unknown"

        uncertain = uncertain_host.search_bound_web(
            operation_ordinal=1,
            payload={"query": "current source"},
        )
        self.assertEqual(uncertain["reason"], "outcome_unknown")
        fixtures._deliver(uncertain_host, operation="web_search", ordinal=1)
        self.assertEqual(uncertain_predicate.frame_checks, [])
        self.assertTrue(uncertain_host.prior_effect_or_commit_uncertainty_recorded())
        self.assertFalse(uncertain_host.relevant_effect_outcomes_are_known())

    def test_native_tool_result_and_terminal_move_are_validated_before_delivery(self) -> None:
        invalid_host, invalid_predicate, _, _, _ = self.collaborators.host(
            memory_mode="disabled",
            native_roles=(SequentialMoveRole.WEB_SEARCH,),
        )
        invalid_web = self.collaborators.web
        assert invalid_web is not None
        invalid_web.result["sources"][0]["source_ordinal"] = 2

        invalid = invalid_host.search_bound_web(
            operation_ordinal=1,
            payload={"query": "current source"},
        )
        self.assertEqual(invalid["reason"], "response_invalid")
        fixtures._deliver(invalid_host, operation="web_search", ordinal=1)
        self.assertEqual(
            invalid_predicate.frame_checks,
            [(SequentialMoveRole.WEB_SEARCH, 1)],
        )
        self.assertFalse(invalid_host.prior_effect_or_commit_uncertainty_recorded())

        drifted_host, drifted_predicate, _, _, _ = self.collaborators.host(
            memory_mode="disabled",
            native_roles=(SequentialMoveRole.IMAGE_GENERATION,),
        )
        drifted_image = self.collaborators.image
        assert drifted_image is not None
        drifted_image.next_sequence = 7

        drifted = drifted_host.generate_bound_image(
            operation_ordinal=1,
            payload={"prompt": "render one image", "display_name": "generated.png"},
        )
        self.assertEqual(drifted["reason"], "outcome_unknown")
        fixtures._deliver(drifted_host, operation="image_generation", ordinal=1)
        self.assertEqual(drifted_predicate.frame_checks, [])
        self.assertTrue(drifted_host.prior_effect_or_commit_uncertainty_recorded())

    def test_native_tool_callbacks_freeze_with_completion_and_cancellation(self) -> None:
        host, _, _, _, _ = self.collaborators.host(
            memory_mode="disabled",
            native_roles=(
                SequentialMoveRole.IMAGE_GENERATION,
                SequentialMoveRole.WEB_SEARCH,
            ),
        )
        image = self.collaborators.image
        web = self.collaborators.web
        assert image is not None
        assert web is not None
        host.freeze_callbacks()
        self.assertTrue(image.frozen)
        self.assertTrue(web.frozen)

        cancelled_host, _, _, _, _ = self.collaborators.host(
            memory_mode="disabled",
            native_roles=(
                SequentialMoveRole.IMAGE_GENERATION,
                SequentialMoveRole.WEB_SEARCH,
            ),
        )
        cancelled_image = self.collaborators.image
        cancelled_web = self.collaborators.web
        assert cancelled_image is not None
        assert cancelled_web is not None
        cancelled_host.revoke_callbacks_for_cancellation()
        self.assertTrue(cancelled_image.frozen)
        self.assertTrue(cancelled_web.frozen)

    def test_activity_is_transient_ordered_and_sink_failure_is_non_fatal(self) -> None:
        emitted: list[tuple[str, dict[str, str]]] = []

        def failing_sink(kind: str, payload) -> None:
            emitted.append((kind, dict(payload)))
            raise MemoryError("presentation sink failed")

        host, predicate, _, _, _ = self.collaborators.host(
            memory_mode="disabled",
            activity_sink=failing_sink,
        )

        self.assertEqual(
            host.emit_activity(
                operation_ordinal=1,
                payload={
                    "kind": "reasoning_summary",
                    "payload": {"summary": "Planning the next bounded step."},
                },
            ),
            {},
        )
        fixtures._deliver(host, operation="emit_activity", ordinal=1)
        host.seal_base_blocks(
            operation_ordinal=2,
            payload=fixtures._seal_payload(("goal",), start=0),
        )
        fixtures._deliver(host, operation="seal_base", ordinal=2)

        self.assertEqual(
            emitted,
            [
                (
                    "reasoning_summary",
                    {"summary": "Planning the next bounded step."},
                )
            ],
        )
        self.assertEqual(predicate.frame_checks, [])
        state = host.state_snapshot()
        self.assertEqual(state.semantic_operation_count, 2)
        self.assertEqual(state.durable_callback_attempt_count, 0)
        self.assertEqual(state.delivered_frame_count, 2)
        self.assertFalse(state.poisoned)
        self.assertFalse(state.outcome_unknown)

    def test_activity_sink_custody_is_redacted_nonserializable_and_non_fatal(self) -> None:
        attempts = []

        def failing_sink(kind, payload) -> None:
            attempts.append((kind, dict(payload)))
            raise MemoryError("presentation failed")

        custody = _bind_sequential_agent_activity_sink(failing_sink)
        assert custody is not None
        self.assertEqual(repr(custody), "<sequential Agent activity sink>")
        custody.emit("status", {"message": "Working."})
        self.assertEqual(attempts, [("status", {"message": "Working."})])
        for operation in (
            lambda: copy.copy(custody),
            lambda: copy.deepcopy(custody),
            lambda: pickle.dumps(custody),
        ):
            with self.assertRaises(TypeError):
                operation()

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

    def test_freeze_proof_rejects_substituted_or_nonquiescent_protocol_custody(self) -> None:
        host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        other, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        host.freeze_callbacks()
        other.freeze_callbacks()
        protocol = host._callback_protocol

        for substitute in (object(), other._callback_protocol):
            with (
                self.subTest(substitute=type(substitute).__name__),
                patch.object(host, "_callback_protocol", substitute),
                self.assertRaises(TypeError),
            ):
                _create_host_callbacks_freeze_proof(host_session=host)

        for attribute, substitute in (
            ("_lock", threading.RLock()),
            ("_run_id", "another-run"),
            ("_owner_thread_id", -1),
            ("_predicate", object()),
            ("_frozen", False),
            ("_operation_active", ("model_inference", 1)),
        ):
            with (
                self.subTest(attribute=attribute),
                patch.object(protocol, attribute, substitute),
                self.assertRaises(TypeError),
            ):
                _create_host_callbacks_freeze_proof(host_session=host)

        proof = _create_host_callbacks_freeze_proof(host_session=host)
        self.assertEqual(proof.run_id, host.run_id)
        self.assertTrue(proof.callbacks_frozen)
        self.assertTrue(proof.no_active_callback)


if __name__ == "__main__":
    unittest.main()
