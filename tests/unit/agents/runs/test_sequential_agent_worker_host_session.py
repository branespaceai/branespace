from __future__ import annotations

import copy
import pickle
import threading
import unittest
from types import SimpleNamespace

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
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from tests.unit.agents.runs import _sequential_agent_worker_host_fixtures as fixtures


class SequentialAgentWorkerHostSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.collaborators = fixtures._ConcreteCollaboratorHarness(self)

    def _image_host(self, *, execution_profile: str | None = None):
        host, predicate, _, _, _ = self.collaborators.host(
            memory_mode="disabled",
            native_roles=(SequentialMoveRole.IMAGE_GENERATION,),
            native_execution_profile=execution_profile,
        )
        image = self.collaborators.image
        assert image is not None
        return host, predicate, image

    def _native_tools_host(self):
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
        return host, predicate, model, image, web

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

    def test_native_image_metadata_bound_and_execution_profile_compatibility(self) -> None:
        maximum_image_bytes = 8 * 1024 * 1024
        for execution_profile in (
            "agent.run.sequential.conversation_tools_trusted_host.v4",
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
        ):
            with self.subTest(execution_profile=execution_profile):
                host, _, image = self._image_host(execution_profile=execution_profile)
                image.result["artifact"]["size_bytes"] = maximum_image_bytes

                result = _generate_image(host)

                self.assertEqual(result["artifact"]["size_bytes"], maximum_image_bytes)
                fixtures._deliver(host, operation="image_generation", ordinal=1)

        oversized_host, _, oversized_image = self._image_host()
        oversized_image.result["artifact"]["size_bytes"] = maximum_image_bytes + 1

        oversized = _generate_image(oversized_host)

        self.assertEqual(oversized["reason"], "response_invalid")
        fixtures._deliver(oversized_host, operation="image_generation", ordinal=1)

    def test_absent_native_tool_fails_without_allocating_a_durable_ordinal(self) -> None:
        host, predicate, _, _, _ = self.collaborators.host(memory_mode="disabled")

        result = _generate_image(host)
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
        known_host, known_predicate, known_image = self._image_host()
        known_image.failure_reason = "provider_failed"

        known = _generate_image(known_host)
        self.assertEqual(known["reason"], "provider_failed")
        fixtures._deliver(known_host, operation="image_generation", ordinal=1)
        self.assertEqual(
            known_predicate.frame_checks,
            [(SequentialMoveRole.IMAGE_GENERATION, 1)],
        )
        self.assertFalse(known_host.prior_effect_or_commit_uncertainty_recorded())

        rejected_host, rejected_predicate, rejected_image = self._image_host()
        rejected_image.failure_reason = "request_invalid"

        rejected = _generate_image(rejected_host)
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

    def test_native_tool_callbacks_freeze_with_completion_and_cancellation(self) -> None:
        host, _, _, image, web = self._native_tools_host()
        host.freeze_callbacks()
        self.assertTrue(image.frozen)
        self.assertTrue(web.frozen)

        cancelled_host, _, _, cancelled_image, cancelled_web = self._native_tools_host()
        cancelled_host.revoke_callbacks_for_cancellation()
        self.assertTrue(cancelled_image.frozen)
        self.assertTrue(cancelled_web.frozen)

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

    def test_delivery_first_holds_same_lock_through_fake_enqueue(self) -> None:
        host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        _seal_goal(host, ordinal=1)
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
        _seal_goal(failed_host, ordinal=1)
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


def _seal_goal(host, *, ordinal: int):
    return host.seal_base_blocks(
        operation_ordinal=ordinal,
        payload=fixtures._seal_payload(("goal",), start=0),
    )


def _generate_image(host):
    return host.generate_bound_image(
        operation_ordinal=1,
        payload={"prompt": "render one image", "display_name": "generated.png"},
    )


if __name__ == "__main__":
    unittest.main()
