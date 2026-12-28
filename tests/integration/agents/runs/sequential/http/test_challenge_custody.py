from __future__ import annotations

import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpChallengeAbandonReason,
    SequentialHttpChallengeOwnerShutdownError,
    SequentialHttpChallengeStartDisposition,
    SequentialHttpChallengeStartError,
    SequentialHttpOperationApprovalDecisionState,
    SequentialHttpOperationApprovalQueryState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
)
from tests.integration.agents.runs.sequential.http.challenge_custody_fixtures import (
    _Behavior,
    _cancellation_command,
    _cancellation_preflight_and_reservation,
    _id,
    _initial_command,
    _manager,
    _operation_command,
    _preparation,
    _safe_close,
    _start_preflight_and_reservation,
)


class SequentialHttpChallengeCustodyTests(unittest.TestCase):
    def _prepare(self, behavior: _Behavior, **manager_options):
        manager = _manager(behavior, **manager_options)
        self.addCleanup(_safe_close, manager)
        result = behavior.preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)
        return manager, result

    def test_web_prepare_decide_start_and_live_controls_preserve_owner_affinity(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation, block_start=True)
        manager = _manager(behavior)
        self.addCleanup(_safe_close, manager)
        result = preparation.prepare_result
        assert result is not None

        self.assertEqual(manager.prepare(result.challenge_packet.prepare_request), preparation)
        decision = manager.decide_initial_approval(
            challenge_id=result.challenge_packet.challenge_id,
            command=_initial_command(result),
        )
        self.assertIs(decision.state, SequentialRunApprovalDecisionResultState.APPROVED)
        start_preflight, start_reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="web-start-one",
        )

        with ThreadPoolExecutor(max_workers=1) as pool, ExitStack() as release:
            release.callback(behavior.finish_start.set)
            start = pool.submit(
                manager.start_run,
                preflight=start_preflight,
                reservation=start_reservation,
            )
            self.assertTrue(behavior.start_entered.wait(1.0))
            query = manager.get_computer_operation_approval(
                challenge_id=_id(1),
                presenter_session_id=_id(14),
            )
            self.assertIs(query.state, SequentialHttpOperationApprovalQueryState.NONE)
            operation = _operation_command()
            operation_result = manager.decide_computer_operation_approval(
                challenge_id=_id(1),
                command=operation,
            )
            self.assertIs(
                operation_result.state,
                SequentialHttpOperationApprovalDecisionState.APPROVED,
            )
            cancellation_command = _cancellation_command()
            cancellation_preflight, cancellation_reservation = (
                _cancellation_preflight_and_reservation(
                    manager,
                    cancellation_command,
                    idempotency_key="web-cancel-one",
                )
            )
            cancelled = manager.cancel_run(
                preflight=cancellation_preflight,
                reservation=cancellation_reservation,
            )
            self.assertIs(cancelled.state, AgentRunSequentialCommandResultState.CANCELLED)
            self.assertIs(
                start.result(timeout=1.0).state, AgentRunSequentialCommandResultState.FAILED
            )

        evidence = manager.close()
        self.assertTrue(evidence.complete)
        self.assertEqual(behavior.decide_count, 1)
        self.assertEqual(behavior.start_count, 1)
        self.assertEqual(behavior.operation_decisions, [operation])
        owner_thread_ids = {thread_id for _, thread_id in behavior.owner_calls}
        self.assertEqual(len(owner_thread_ids), 1)
        self.assertNotIn(threading.get_ident(), owner_thread_ids)

    def test_owner_start_dispositions_survive_the_challenge_lane(self) -> None:
        for disposition in SequentialHttpChallengeStartDisposition:
            with self.subTest(disposition=disposition.value):
                preparation = _preparation(web=True)
                behavior = _Behavior(
                    preparation,
                    start_error=SequentialHttpChallengeStartError(disposition),
                )
                manager, result = self._prepare(behavior)
                manager.decide_initial_approval(
                    challenge_id=result.challenge_packet.challenge_id,
                    command=_initial_command(result),
                )
                preflight, reservation = _start_preflight_and_reservation(
                    manager,
                    result,
                    idempotency_key=f"typed-start-{disposition.value}",
                )

                with self.assertRaises(SequentialHttpChallengeStartError) as raised:
                    manager.start_run(preflight=preflight, reservation=reservation)

                self.assertIs(raised.exception.disposition, disposition)
                self.assertEqual(behavior.start_count, 1)
                self.assertEqual(
                    behavior.abandon_reasons,
                    [SequentialHttpChallengeAbandonReason.START_OUTCOME_UNKNOWN],
                )
                self.assertTrue(manager.close().complete)

    def test_shutdown_of_claimed_lane_uses_published_control_and_joins(self) -> None:
        behavior = _Behavior(_preparation(web=True), block_start=True, host_shutdown_failures=1)
        manager, result = self._prepare(behavior)
        manager.decide_initial_approval(
            challenge_id=_id(1),
            command=_initial_command(result),
        )
        preflight, reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="shutdown-live-start",
        )

        with ThreadPoolExecutor(max_workers=1) as pool, ExitStack() as release:
            release.callback(behavior.finish_start.set)
            start = pool.submit(
                manager.start_run,
                preflight=preflight,
                reservation=reservation,
            )
            self.assertTrue(behavior.start_entered.wait(1.0))
            manager.begin_shutdown()
            evidence = manager.finish_shutdown()
            with self.assertRaises(SequentialHttpChallengeStartError) as start_error:
                start.result(timeout=1.0)
            self.assertEqual(start_error.exception.disposition.value, "outcome_unknown")
        self.assertTrue(evidence.complete)
        self.assertEqual(behavior.host_shutdown_count, 2)

    def test_shutdown_evidence_blocks_teardown_while_any_owner_thread_is_live(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(
            preparation,
            block_start=True,
            ignore_host_shutdown=True,
        )
        manager, result = self._prepare(behavior, shutdown_wait_seconds=0.05)
        manager.decide_initial_approval(
            challenge_id=_id(1),
            command=_initial_command(result),
        )
        preflight, reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="stubborn-owner-start",
        )

        with ThreadPoolExecutor(max_workers=1) as pool, ExitStack() as release:
            release.callback(behavior.finish_start.set)
            start = pool.submit(
                manager.start_run,
                preflight=preflight,
                reservation=reservation,
            )
            self.assertTrue(behavior.start_entered.wait(1.0))
            manager.begin_shutdown()
            with self.assertRaises(SequentialHttpChallengeOwnerShutdownError) as raised:
                manager.finish_shutdown()
            self.assertEqual(raised.exception.evidence.owner_threads_closed, 0)
            self.assertFalse(raised.exception.evidence.complete)

            behavior.finish_start.set()
            with self.assertRaises(SequentialHttpChallengeStartError) as start_error:
                start.result(timeout=1.0)
            self.assertIs(
                start_error.exception.disposition,
                SequentialHttpChallengeStartDisposition.OUTCOME_UNKNOWN,
            )
            self.assertTrue(manager.finish_shutdown().complete)

    def test_permanent_abandon_failure_is_bounded_and_returns_fail_closed_evidence(self) -> None:
        behavior = _Behavior(_preparation(web=True), abandon_always_fails=True)
        manager, _ = self._prepare(behavior, settlement_max_attempts=2)

        started_at = time.monotonic()
        manager.begin_shutdown()
        with self.assertRaises(SequentialHttpChallengeOwnerShutdownError) as raised:
            manager.finish_shutdown()
        elapsed = time.monotonic() - started_at

        evidence = raised.exception.evidence
        self.assertLess(elapsed, 0.5)
        self.assertFalse(evidence.complete)
        self.assertTrue(evidence.admission_fenced)
        self.assertEqual(evidence.owner_lanes_observed, 1)
        self.assertEqual(evidence.owner_threads_closed, 1)
        self.assertEqual(evidence.destructive_settlement_failures, 1)
        self.assertEqual(behavior.abandon_count, 2)
        self.assertEqual(behavior.close_count, 1)
        with self.assertRaises(SequentialHttpChallengeOwnerShutdownError) as repeated:
            manager.finish_shutdown()
        self.assertEqual(repeated.exception.evidence, evidence)


if __name__ == "__main__":
    unittest.main()
