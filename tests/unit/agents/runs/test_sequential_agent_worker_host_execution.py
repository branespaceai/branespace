from __future__ import annotations

import copy
import pickle
import threading
import unittest

from branespace.app.services.agents.runs.sequential.execution.host.session import (
    SequentialAgentWorkerHostSessionUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_execution import (
    SequentialAgentCancellationAttemptReservation,
    SequentialAgentCancellationContinuation,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialCancellationResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    SequentialAgentLiveCancellationUnavailable,
    _create_sequential_agent_live_cancellation_control_slot,
    _SequentialAgentRunLiveCancellationControl,
)
from tests.unit.agents.runs import _sequential_agent_worker_host_fixtures as fixtures


class SequentialAgentWorkerHostExecutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.collaborators = fixtures._ConcreteCollaboratorHarness(self)

    def test_reserved_cancellation_wins_and_owner_waits_for_exact_result(self) -> None:
        host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        worker = self.collaborators.worker_state(host)
        allow_publication = threading.Event()
        published: list[SequentialCancellationResult] = []
        reservations: list[SequentialAgentCancellationAttemptReservation] = []
        failures: list[BaseException] = []
        host.mark_worker_execution_started()

        def cancel() -> None:
            try:
                reservation = host.reserve_cancellation_attempt()
                self.assertIsNotNone(reservation)
                assert reservation is not None
                reservations.append(reservation)
                host.terminate_and_reap_worker(reason_code="operator_cancelled")
                result, _ = fixtures._cancellation_result(host)
                allow_publication.wait(timeout=2)
                host.publish_cancellation_result(reservation, result)
                published.append(result)
            except BaseException as exc:
                failures.append(exc)

        canceller = threading.Thread(target=cancel)
        canceller.start()
        self.assertTrue(worker.terminated.wait(timeout=2))
        self.assertTrue(host.cancellation_requested())
        host.mark_worker_execution_returned()
        timer = threading.Timer(0.05, allow_publication.set)
        timer.start()
        continuation = host.claim_cancellation_continuation(timeout_seconds=1.0)
        timer.join(timeout=2)
        canceller.join(timeout=2)

        self.assertFalse(canceller.is_alive())
        self.assertEqual(failures, [])
        self.assertIsInstance(continuation, SequentialAgentCancellationContinuation)
        assert continuation is not None
        self.assertEqual(continuation.run_id, fixtures._RUN_ID)
        self.assertEqual(continuation.session_id, fixtures._SESSION_ID)
        self.assertIs(continuation.result, published[0])
        self.assertIs(continuation.custody, published[0].revocation_custody)
        self.assertEqual(worker.terminate_count, 1)
        for guarded in (reservations[0], continuation):
            for operation in (
                lambda guarded=guarded: copy.copy(guarded),
                lambda guarded=guarded: copy.deepcopy(guarded),
                lambda guarded=guarded: pickle.dumps(guarded),
            ):
                with self.assertRaises(TypeError):
                    operation()
        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            host.claim_cancellation_continuation(timeout_seconds=0)
        host.finish_execution_ownership()
        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            host.publish_cancellation_result(reservations[0], published[0])

    def test_cancellation_result_rejects_affinity_and_reservation_substitution(self) -> None:
        host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        host.mark_worker_execution_started()
        reservation = host.reserve_cancellation_attempt()
        self.assertIsInstance(reservation, SequentialAgentCancellationAttemptReservation)
        assert reservation is not None
        host.terminate_and_reap_worker(reason_code="operator_cancelled")
        host.mark_worker_execution_returned()
        original_evidence = host.worker_session.termination_evidence
        assert original_evidence is not None
        wrong_session = fixtures._replacement_termination_evidence(
            original_evidence,
            session_id=fixtures._OTHER_RUN_ID,
        )
        wrong_generation = fixtures._replacement_termination_evidence(
            original_evidence,
            worker_generation_id=fixtures._OTHER_GENERATION_ID,
        )
        substitutions = (
            fixtures._cancellation_result(host, run_id=fixtures._OTHER_RUN_ID)[0],
            fixtures._cancellation_result(host, owner=object())[0],
            fixtures._cancellation_result(host, worker_session=object())[0],
            fixtures._cancellation_result(host, runtime_evidence=wrong_session)[0],
            fixtures._cancellation_result(host, runtime_evidence=wrong_generation)[0],
        )
        for result in substitutions:
            with (
                self.subTest(result=result),
                self.assertRaises(SequentialAgentWorkerHostSessionUnavailable),
            ):
                host.publish_cancellation_result(reservation, result)

        other, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        other.mark_worker_execution_started()
        other_reservation = other.reserve_cancellation_attempt()
        assert other_reservation is not None
        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            host.publish_cancellation_result(
                other_reservation,
                fixtures._cancellation_result(host)[0],
            )
        result, _ = fixtures._cancellation_result(host)
        host.publish_cancellation_result(reservation, result)
        continuation = host.claim_cancellation_continuation(timeout_seconds=0)
        self.assertIsNotNone(continuation)
        host.finish_execution_ownership()

    def test_reservation_can_only_be_published_by_its_exact_thread(self) -> None:
        host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        host.mark_worker_execution_started()
        reservation = host.reserve_cancellation_attempt()
        assert reservation is not None
        failures: list[BaseException] = []

        def publish_from_wrong_thread() -> None:
            try:
                host.publish_cancellation_result(
                    reservation,
                    SequentialCancellationResult(
                        state="revision_conflict",
                        reason_code="delegation_revision_changed",
                        delegation_revision=2,
                    ),
                )
            except BaseException as exc:
                failures.append(exc)

        publisher = threading.Thread(target=publish_from_wrong_thread)
        publisher.start()
        publisher.join(timeout=2)
        self.assertEqual(len(failures), 1)
        self.assertIsInstance(failures[0], SequentialAgentWorkerHostSessionUnavailable)

        result = SequentialCancellationResult(
            state="revision_conflict",
            reason_code="delegation_revision_changed",
            delegation_revision=2,
        )
        host.publish_cancellation_result(reservation, result)
        self.assertFalse(host.cancellation_requested())
        retry = host.reserve_cancellation_attempt()
        self.assertIsNotNone(retry)
        assert retry is not None
        host.publish_cancellation_result(
            retry,
            SequentialCancellationResult(
                state="unavailable",
                reason_code="sequential agent cancellation is unavailable.",
            ),
        )
        host.mark_worker_execution_returned()
        self.assertIsNone(host.claim_cancellation_continuation(timeout_seconds=0))
        host.finish_execution_ownership()

    def test_no_effect_result_releases_owner_wait_after_worker_return(self) -> None:
        host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        host.mark_worker_execution_started()
        reserved = threading.Event()
        release = threading.Event()
        failures: list[BaseException] = []
        result = SequentialCancellationResult(
            state="revision_conflict",
            reason_code="delegation_revision_changed",
            delegation_revision=2,
        )

        def classify_without_signal() -> None:
            try:
                reservation = host.reserve_cancellation_attempt()
                if reservation is None:
                    raise AssertionError("cancellation reservation was unavailable")
                reserved.set()
                if not release.wait(timeout=2):
                    raise AssertionError("no-effect release was not permitted")
                host.publish_cancellation_result(reservation, result)
            except BaseException as exc:
                failures.append(exc)

        classifier = threading.Thread(target=classify_without_signal)
        classifier.start()
        self.assertTrue(reserved.wait(timeout=2))
        host.mark_worker_execution_returned()
        timer = threading.Timer(0.05, release.set)
        timer.start()
        continuation = host.claim_cancellation_continuation(timeout_seconds=1)
        timer.join(timeout=2)
        classifier.join(timeout=2)

        self.assertFalse(classifier.is_alive())
        self.assertEqual(failures, [])
        self.assertFalse(host.cancellation_requested())
        self.assertIsNone(continuation)
        host.finish_execution_ownership()

    def test_worker_return_wins_barrier_and_late_cancellation_cannot_signal(self) -> None:
        host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        worker = self.collaborators.worker_state(host)
        host.mark_worker_execution_started()
        host.mark_worker_execution_returned()

        self.assertIsNone(host.reserve_cancellation_attempt())
        self.assertFalse(host.cancellation_requested())
        self.assertIsNone(host.claim_cancellation_continuation(timeout_seconds=0))
        self.assertEqual(worker.terminate_count, 0)
        host.finish_execution_ownership()
        self.assertIsNone(host.reserve_cancellation_attempt())
        self.assertEqual(worker.terminate_count, 0)

    def test_terminal_cancellation_reservation_requires_the_original_returned_owner(self):
        host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            host._reserve_terminal_cancellation_attempt()
        host.mark_worker_execution_started()
        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            host._reserve_terminal_cancellation_attempt()
        host.mark_worker_execution_returned()
        failures = []

        def foreign():
            try:
                host._reserve_terminal_cancellation_attempt()
            except SequentialAgentWorkerHostSessionUnavailable as error:
                failures.append(error)

        thread = threading.Thread(target=foreign)
        thread.start()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(failures), 1)
        self.assertIsNone(host.reserve_cancellation_attempt())
        reservation = host._reserve_terminal_cancellation_attempt()
        self.assertIsNotNone(reservation)
        self.assertIsNone(host._reserve_terminal_cancellation_attempt())
        host.publish_cancellation_result(
            reservation,
            SequentialCancellationResult(
                state="unavailable",
                reason_code="sequential agent cancellation is unavailable.",
            ),
        )
        self.assertIsNone(host.claim_cancellation_continuation(timeout_seconds=0))
        host.finish_execution_ownership()
        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            host._reserve_terminal_cancellation_attempt()

    def test_execution_wait_and_claim_remain_owner_thread_affine(self) -> None:
        host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        host.mark_worker_execution_started()
        failures: list[BaseException] = []

        def misuse_owner_methods() -> None:
            for method in (
                host.mark_worker_execution_returned,
                lambda: host.claim_cancellation_continuation(timeout_seconds=0),
                host.finish_execution_ownership,
            ):
                try:
                    method()
                except BaseException as exc:
                    failures.append(exc)

        thread = threading.Thread(target=misuse_owner_methods)
        thread.start()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(failures), 3)
        self.assertTrue(
            all(
                isinstance(error, SequentialAgentWorkerHostSessionUnavailable) for error in failures
            )
        )
        host.mark_worker_execution_returned()
        self.assertIsNone(host.claim_cancellation_continuation(timeout_seconds=0))
        host.finish_execution_ownership()

    def test_timed_out_handoff_has_exact_outcome_unknown_owner_release(self) -> None:
        host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        host.mark_worker_execution_started()
        reservation = host.reserve_cancellation_attempt()
        assert reservation is not None
        host.mark_worker_execution_returned()

        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            host.claim_cancellation_continuation(timeout_seconds=0)
        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            host.finish_execution_ownership()
        host.finish_execution_ownership_after_failed_handoff()
        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            host.publish_cancellation_result(
                reservation,
                SequentialCancellationResult(
                    state="outcome_unknown",
                    reason_code="sequential agent cancellation outcome is unknown.",
                ),
            )

    def test_live_control_slot_publishes_exactly_once_without_polling(self) -> None:
        slot = _create_sequential_agent_live_cancellation_control_slot()
        control = object.__new__(_SequentialAgentRunLiveCancellationControl)
        claimed: list[_SequentialAgentRunLiveCancellationControl] = []
        failures: list[BaseException] = []

        def wait() -> None:
            try:
                claimed.append(slot.wait_for_control(timeout_seconds=1))
            except BaseException as exc:
                failures.append(exc)

        waiter = threading.Thread(target=wait)
        waiter.start()
        slot._publish_from_owner(control)
        waiter.join(timeout=2)

        self.assertFalse(waiter.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(claimed, [control])
        for guarded in (slot,):
            for operation in (
                lambda guarded=guarded: copy.copy(guarded),
                lambda guarded=guarded: copy.deepcopy(guarded),
                lambda guarded=guarded: pickle.dumps(guarded),
            ):
                with self.assertRaises(TypeError):
                    operation()
        with self.assertRaises(SequentialAgentLiveCancellationUnavailable):
            slot._publish_from_owner(control)
        slot._close_from_owner()

    def test_live_control_slot_close_unblocks_waiter_without_a_control(self) -> None:
        slot = _create_sequential_agent_live_cancellation_control_slot()
        failures: list[BaseException] = []

        def wait() -> None:
            try:
                slot.wait_for_control(timeout_seconds=1)
            except BaseException as exc:
                failures.append(exc)

        waiter = threading.Thread(target=wait)
        waiter.start()
        slot._close_from_owner()
        waiter.join(timeout=2)

        self.assertFalse(waiter.is_alive())
        self.assertEqual(len(failures), 1)
        self.assertIsInstance(failures[0], SequentialAgentLiveCancellationUnavailable)


if __name__ == "__main__":
    unittest.main()
