from __future__ import annotations

import copy
import pickle
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from branespace.app.services.agents.runs.sequential.execution.foreground.activity import (
    _bind_sequential_agent_activity_sink,
)
from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpCancellationCommand,
    SequentialHttpChallengeAbandonReason,
    SequentialHttpChallengeCustodyManager,
    SequentialHttpChallengeOwnerShutdownError,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpChallengeStartDisposition,
    SequentialHttpChallengeStartError,
    SequentialHttpOperationApprovalDecisionState,
    SequentialHttpOperationApprovalQueryState,
    SequentialHttpStartCommand,
)
from branespace.app.services.agents.runs.sequential.http.challenge.lane import (
    _TypedReply,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
)
from tests.integration.agents.runs.sequential.http.challenge_custody_fixtures import (
    _TOKEN,
    _Behavior,
    _cancellation_preflight_and_reservation,
    _FakeOwnerFactory,
    _id,
    _initial_command,
    _manager,
    _operation_command,
    _preparation,
    _safe_close,
    _start_preflight_and_reservation,
    _UtcClock,
)
from tests.support.agents.sequential.http_cancellation import (
    FakeSequentialHttpCancellationPreflightReader,
)


class SequentialHttpChallengeCustodyTests(unittest.TestCase):
    def test_web_prepare_decide_start_and_live_controls_preserve_owner_affinity(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation, block_start=True)
        manager = _manager(behavior)
        self.addCleanup(_safe_close, manager)
        self.addCleanup(behavior.finish_start.set)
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

        with ThreadPoolExecutor(max_workers=1) as pool:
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
            cancellation_command = SequentialHttpCancellationCommand(
                job_id=_id(3),
                run_id=_id(4),
                expected_delegation_revision=1,
            )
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

    def test_null_presenter_cli_cas_is_classified_before_one_use_start(self) -> None:
        preparation = _preparation(web=False)
        behavior = _Behavior(preparation)
        manager = _manager(behavior)
        self.addCleanup(_safe_close, manager)
        result = preparation.prepare_result
        assert result is not None

        manager.prepare(result.challenge_packet.prepare_request)
        decision = manager.classify_initial_approval(challenge_id=_id(1))
        self.assertIs(decision.state, SequentialRunApprovalDecisionResultState.APPROVED)
        preflight, reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="cli-approved-start",
        )
        started = manager.start_run(preflight=preflight, reservation=reservation)

        self.assertIs(started.state, AgentRunSequentialCommandResultState.FAILED)
        self.assertEqual(behavior.classify_count, 1)
        self.assertEqual(behavior.decide_count, 0)
        self.assertEqual(behavior.start_count, 1)
        self.assertTrue(manager.close().complete)

    def test_start_lane_forwards_process_local_activity_sink_without_invoking_it(self) -> None:
        preparation = _preparation(web=False)
        behavior = _Behavior(preparation)
        manager = _manager(behavior)
        self.addCleanup(_safe_close, manager)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)
        manager.classify_initial_approval(challenge_id=_id(1))
        preflight, reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="cli-start-with-activity",
        )

        emitted = []

        def activity_sink(kind, payload) -> None:
            emitted.append((kind, dict(payload)))

        started = manager.start_run(
            preflight=preflight,
            reservation=reservation,
            activity_sink=_bind_sequential_agent_activity_sink(activity_sink),
        )

        self.assertIs(started.state, AgentRunSequentialCommandResultState.FAILED)
        self.assertEqual(emitted, [])
        assert behavior.start_activity_sink is not None
        behavior.start_activity_sink.emit("status", {"message": "forwarded"})
        self.assertEqual(emitted, [("status", {"message": "forwarded"})])

    def test_owner_start_dispositions_survive_the_challenge_lane(self) -> None:
        for disposition in SequentialHttpChallengeStartDisposition:
            with self.subTest(disposition=disposition.value):
                preparation = _preparation(web=True)
                behavior = _Behavior(
                    preparation,
                    start_error=SequentialHttpChallengeStartError(disposition),
                )
                manager = _manager(behavior)
                self.addCleanup(_safe_close, manager)
                result = preparation.prepare_result
                assert result is not None
                manager.prepare(result.challenge_packet.prepare_request)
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

    def test_expiry_retries_destructive_abandon_then_closes_and_forgets(self) -> None:
        clock = _UtcClock(datetime(2026, 8, 2, 10, 0, 1, tzinfo=UTC))
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation, abandon_failures=1)
        manager = _manager(behavior, clock=clock)
        self.addCleanup(_safe_close, manager)
        result = preparation.prepare_result
        assert result is not None

        manager.prepare(result.challenge_packet.prepare_request)
        clock.set(datetime(2026, 8, 2, 10, 5, 0, tzinfo=UTC))
        self.assertTrue(behavior.owner_closed.wait(1.0))
        with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
            manager.classify_initial_approval(challenge_id=_id(1))

        evidence = manager.close()
        self.assertTrue(evidence.complete)
        self.assertEqual(behavior.abandon_count, 2)
        self.assertEqual(
            behavior.abandon_reasons,
            [
                SequentialHttpChallengeAbandonReason.EXPIRED,
                SequentialHttpChallengeAbandonReason.EXPIRED,
            ],
        )
        self.assertEqual(behavior.close_count, 1)

    def test_split_shutdown_fences_admission_then_settles_prepared_lane(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation)
        manager = _manager(behavior)
        self.addCleanup(_safe_close, manager)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)

        manager.begin_shutdown()
        with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
            manager.prepare(result.challenge_packet.prepare_request)
        evidence = manager.finish_shutdown()

        self.assertTrue(evidence.complete)
        self.assertEqual(evidence.owner_lanes_observed, 1)
        self.assertEqual(evidence.owner_threads_closed, 1)
        self.assertEqual(
            behavior.abandon_reasons,
            [SequentialHttpChallengeAbandonReason.HOST_SHUTDOWN],
        )
        self.assertTrue(manager.close().complete)

    def test_shutdown_of_claimed_lane_uses_published_control_and_joins(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation, block_start=True, host_shutdown_failures=1)
        manager = _manager(behavior)
        self.addCleanup(_safe_close, manager)
        self.addCleanup(behavior.finish_start.set)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)
        manager.decide_initial_approval(
            challenge_id=_id(1),
            command=_initial_command(result),
        )
        preflight, reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="shutdown-live-start",
        )

        with ThreadPoolExecutor(max_workers=1) as pool:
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
        manager = _manager(behavior, shutdown_wait_seconds=0.05)
        self.addCleanup(_safe_close, manager)
        self.addCleanup(behavior.finish_start.set)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)
        manager.decide_initial_approval(
            challenge_id=_id(1),
            command=_initial_command(result),
        )
        preflight, reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="stubborn-owner-start",
        )

        with ThreadPoolExecutor(max_workers=1) as pool:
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

    def test_new_manager_never_reconstructs_prior_custody_and_values_are_redacted(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation)
        factory = _FakeOwnerFactory(behavior)
        clock = _UtcClock(datetime(2026, 8, 2, 10, 0, 1, tzinfo=UTC))
        first = SequentialHttpChallengeCustodyManager(
            owner_factory=factory,
            cancellation_preflight_reader=FakeSequentialHttpCancellationPreflightReader(
                delegation_id=_id(5)
            ),
            utc_now=clock,
            max_wake_seconds=0.01,
            abandon_retry_seconds=0.001,
            shutdown_wait_seconds=0.5,
        )
        second = SequentialHttpChallengeCustodyManager(
            owner_factory=factory,
            cancellation_preflight_reader=FakeSequentialHttpCancellationPreflightReader(
                delegation_id=_id(5)
            ),
            utc_now=clock,
            max_wake_seconds=0.01,
            abandon_retry_seconds=0.001,
            shutdown_wait_seconds=0.5,
        )
        self.addCleanup(_safe_close, first)
        self.addCleanup(_safe_close, second)
        result = preparation.prepare_result
        assert result is not None
        returned = first.prepare(result.challenge_packet.prepare_request)

        with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
            second.classify_initial_approval(challenge_id=_id(1))
        self.assertEqual(len(factory.owners), 1)
        for value in (
            first,
            returned,
            SequentialHttpStartCommand(result.challenge_packet),
            _initial_command(result),
        ):
            self.assertNotIn(_TOKEN, repr(value))
            self.assertNotIn("sensitive owner custody test", repr(value))
        with self.assertRaises(TypeError):
            copy.copy(first)
        with self.assertRaises(TypeError):
            pickle.dumps(first)

        self.assertTrue(first.close().complete)
        self.assertTrue(second.close().complete)

    def test_permanent_abandon_failure_is_bounded_and_returns_fail_closed_evidence(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation, abandon_always_fails=True)
        manager = _manager(behavior, settlement_max_attempts=2)
        self.addCleanup(_safe_close, manager)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)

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

    def test_typed_reply_is_one_use_and_never_silently_returns_none(self) -> None:
        reply: _TypedReply[str] = _TypedReply()
        abort = threading.Event()
        reply.set_result("once")

        self.assertEqual(
            reply.take(abort_event=abort, max_wake_seconds=0.01),
            "once",
        )
        with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
            reply.take(abort_event=abort, max_wake_seconds=0.01)

        pending: _TypedReply[str] = _TypedReply()
        abort.set()
        with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
            pending.take(abort_event=abort, max_wake_seconds=0.001)
        pending.set_result("too late")
        with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
            pending.take(abort_event=abort, max_wake_seconds=0.001)


if __name__ == "__main__":
    unittest.main()
